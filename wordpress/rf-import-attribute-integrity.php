<?php
if ( ! defined( 'ABSPATH' ) ) { exit; }
require_once __DIR__.'/rf-import-transaction.php';
// Язык проверяется по исходным строкам БД: WCML может переводить значения при чтении.
function rf_import_raw_term( $taxonomy, $field, $value ) {
    global $wpdb;
    if ( ! in_array( $field, array( 'term_id', 'slug' ), true ) ) { return null; }
    $where = $field === 'term_id' ? 't.term_id=%d' : 't.slug=%s';
    $rows = $wpdb->get_results( $wpdb->prepare( "SELECT t.term_id,t.name,t.slug,tt.term_taxonomy_id,tt.taxonomy,i.language_code AS lang,i.trid FROM {$wpdb->terms} t JOIN {$wpdb->term_taxonomy} tt USING(term_id) LEFT JOIN {$wpdb->prefix}icl_translations i ON i.element_id=tt.term_taxonomy_id AND i.element_type=CONCAT('tax_',tt.taxonomy) WHERE tt.taxonomy=%s AND {$where}", $taxonomy, $value ), ARRAY_A );
    return count( $rows ) === 1 ? $rows[0] : null;
}

function rf_import_raw_option_issues( $id, $language ) {
    global $wpdb;
    $actual_language = $wpdb->get_var( $wpdb->prepare( "SELECT language_code FROM {$wpdb->prefix}icl_translations WHERE element_type='post_product' AND element_id=%d", $id ) );
    if ( $actual_language !== $language ) { return array( array( 'kind' => 'product_language', 'id' => $id ) ); }
    $issues = array(); $attached = array();
    $relations = $wpdb->get_results( $wpdb->prepare( "SELECT tt.taxonomy,t.term_id,t.name,tt.term_taxonomy_id,i.language_code AS lang FROM {$wpdb->term_relationships} r JOIN {$wpdb->term_taxonomy} tt USING(term_taxonomy_id) JOIN {$wpdb->terms} t USING(term_id) LEFT JOIN {$wpdb->prefix}icl_translations i ON i.element_id=tt.term_taxonomy_id AND i.element_type=CONCAT('tax_',tt.taxonomy) WHERE r.object_id=%d AND LEFT(tt.taxonomy,3)='pa_'", $id ), ARRAY_A );
    foreach ( $relations as $r ) {
        $attached[$r['term_taxonomy_id']] = true;
        if ( isset($r['name']) && !rf_import_label_matches_language($r['name'],$language) ) { $issues[] = array('kind'=>'parent_term_label','term_id'=>(int)$r['term_id']); }
        if ( $r['lang'] !== $language ) { $issues[] = array( 'kind' => 'parent_term_language', 'term_id' => (int) $r['term_id'] ); }
    }
    $values = $wpdb->get_results( $wpdb->prepare( "SELECT m.meta_id,m.meta_key,m.meta_value,v.ID AS variation_id FROM {$wpdb->posts} v JOIN {$wpdb->postmeta} m ON m.post_id=v.ID WHERE v.post_parent=%d AND v.post_type='product_variation' AND v.post_status NOT IN ('trash','auto-draft') AND LEFT(m.meta_key,13)='attribute_pa_' AND m.meta_value<>''", $id ), ARRAY_A );
    // Значения по умолчанию тоже участвуют в выборе варианта.
    $serialized = $wpdb->get_var( $wpdb->prepare( "SELECT meta_value FROM {$wpdb->postmeta} WHERE post_id=%d AND meta_key='_default_attributes' LIMIT 1", $id ) );
    $defaults = maybe_unserialize( $serialized );
    foreach ( is_array( $defaults ) ? $defaults : array() as $tax => $slug ) {
        if ( str_starts_with( $tax, 'pa_' ) && $slug !== '' ) { $values[] = array( 'meta_key' => 'attribute_' . $tax, 'meta_value' => $slug, 'variation_id' => 0 ); }
    }
    foreach ( $values as $v ) {
        $term = rf_import_raw_term( substr( $v['meta_key'], 10 ), 'slug', $v['meta_value'] );
        if ( $term && isset($term['name']) && !rf_import_label_matches_language($term['name'],$language) ) { $issues[] = array('kind'=>'variation_term_label','variation_id'=>(int)$v['variation_id'],'key'=>$v['meta_key']); }
        if ( ! $term || $term['lang'] !== $language || ! isset( $attached[$term['term_taxonomy_id']] ) ) {
            $issues[] = array( 'kind' => 'variation_or_default_term', 'variation_id' => (int) $v['variation_id'], 'key' => $v['meta_key'], 'value' => $v['meta_value'] );
        }
    }
    return $issues;
}

function rf_import_native_defaults( $id, $language, $allowed ) {
    global $wpdb;
    $raw = $wpdb->get_var( $wpdb->prepare( "SELECT meta_value FROM {$wpdb->postmeta} WHERE post_id=%d AND meta_key='_default_attributes' LIMIT 1", $id ) );
    $defaults = maybe_unserialize( $raw );
    if ( ! is_array( $defaults ) ) { return array(); }
    foreach ( $defaults as $tax => $slug ) {
        if ( ! str_starts_with( $tax, 'pa_' ) || $slug === '' ) { continue; }
        $source = rf_import_raw_term( $tax, 'slug', $slug ); $matches = array();
        $aid = wc_attribute_taxonomy_id_by_name( $tax );
        foreach ( array_keys( $allowed[$aid] ?? array() ) as $tid ) {
            $target = rf_import_raw_term( $tax, 'term_id', $tid );
            if ( $source && $target && $target['lang'] === $language && $source['trid'] && $source['trid'] === $target['trid'] ) { $matches[] = $target['slug']; }
        }
        if ( count( $matches ) !== 1 ) { return new WP_Error( 'rf_default_option', 'Не найден однозначный перевод значения по умолчанию', array( 'status' => 409 ) ); }
        $defaults[$tax] = $matches[0];
    }
    return $defaults;
}

// Меняется только порядок и позиции; значения, флаги и названия сохраняются.
function rf_import_distance_last_parent_attributes( $attributes ) {
    if ( ! is_array( $attributes ) || ! isset( $attributes['pa_distance'] ) ) { return $attributes; }
    $distance = $attributes['pa_distance'];
    unset( $attributes['pa_distance'] );
    $attributes['pa_distance'] = $distance;
    $position = 0;
    foreach ( $attributes as &$attribute ) { $attribute['position'] = $position++; }
    unset( $attribute );
    return $attributes;
}

// Проверяем смысл известных общих подписей, а не только языковую метку WPML.
function rf_import_label_matches_language( $name, $language, $english = null ) {
    $normalize = static function($value) { $value=trim(preg_replace('/\\s+/u',' ',(string)$value));return function_exists('mb_strtolower')?mb_strtolower($value,'UTF-8'):strtolower($value); };
    $groups = array(
        array('en'=>array('Walking','Walk'),'pt'=>array('Caminhada'),'es'=>array('Senderismo','Caminata')),
        array('en'=>array('Road running'),'pt'=>array('Corrida de estrada'),'es'=>array('Carrera en carretera','Carrera de carretera','Carrera en ruta')),
        array('en'=>array('Trail Run','Trail running'),'pt'=>array('Corrida de montanha','Trail Run','Trail running'),'es'=>array('Carrera de montaña','Trail Run','Trail running'))
    );
    foreach($groups as $group){$all=array_merge(...array_values($group));$needle=$normalize($english??$name);if(!in_array($needle,array_map($normalize,$all),true))continue;return isset($group[$language])&&in_array($normalize($name),array_map($normalize,$group[$language]),true);}
    return $english !== null ? rf_import_label_matches_language($name,$language) : true;
}

// Снимок берётся до первого INSERT/DELETE, до фильтров старых ID со стороны WPML.
function rf_import_raw_relationships($post_id,$taxonomy,$lock=false) {
    global $wpdb;
    return $wpdb->get_results($wpdb->prepare("SELECT r.term_taxonomy_id,r.term_order FROM {$wpdb->term_relationships} r JOIN {$wpdb->term_taxonomy} tt USING(term_taxonomy_id) WHERE r.object_id=%d AND tt.taxonomy=%s ORDER BY r.term_taxonomy_id".($lock?' FOR UPDATE':''),(int)$post_id,$taxonomy),ARRAY_A);
}
function rf_import_capture_relationships($post_id,$unused,$taxonomy) {
    $key=(int)$post_id.'|'.$taxonomy;
    if(!str_starts_with($taxonomy,'pa_')||get_post_type($post_id)!=='product'||!empty($GLOBALS['rf_term_save_mapping'][$key])||isset($GLOBALS['rf_term_before'][$key]))return;
    foreach(debug_backtrace(DEBUG_BACKTRACE_IGNORE_ARGS,30) as $frame){
        if(($frame['function']??'')==='wp_set_object_terms'){
            $GLOBALS['rf_term_transactions'][$key]=rf_import_transaction_begin();
            $GLOBALS['rf_term_before'][$key]=rf_import_raw_relationships($post_id,$taxonomy,true);return;
        }
    }
}
add_action('add_term_relationship','rf_import_capture_relationships',0,3);
add_action('delete_term_relationships','rf_import_capture_relationships',0,3);
function rf_import_replace_relationships($post_id,$taxonomy,$records) {
    global $wpdb;
    $before=rf_import_raw_relationships($post_id,$taxonomy);
    $transaction=rf_import_transaction_begin();
    try{
        $ids=array_map('intval',array_column($records,'term_taxonomy_id'));
        $extra=$ids?' AND r.term_taxonomy_id NOT IN ('.implode(',',$ids).')':'';
        if($wpdb->query($wpdb->prepare("DELETE r FROM {$wpdb->term_relationships} r JOIN {$wpdb->term_taxonomy} tt USING(term_taxonomy_id) WHERE r.object_id=%d AND tt.taxonomy=%s".$extra,(int)$post_id,$taxonomy))===false)throw new RuntimeException('Could not remove invalid attribute relationships');
        foreach($records as $record){
            if($wpdb->query($wpdb->prepare("INSERT INTO {$wpdb->term_relationships} (object_id,term_taxonomy_id,term_order) VALUES (%d,%d,%d) ON DUPLICATE KEY UPDATE term_order=VALUES(term_order)",(int)$post_id,(int)$record['term_taxonomy_id'],(int)$record['term_order']))===false)throw new RuntimeException('Could not restore attribute relationships');
        }
        $normalize=static function($rows){$out=[];foreach($rows as $r)$out[(int)$r['term_taxonomy_id']]=(int)$r['term_order'];ksort($out);return $out;};
        if($normalize(rf_import_raw_relationships($post_id,$taxonomy))!==$normalize($records))throw new RuntimeException('Stored attribute relationships did not match the requested state');
        rf_import_transaction_end($transaction,true);
    }catch(Throwable $error){rf_import_transaction_end($transaction,false);throw $error;}
    wp_cache_delete((int)$post_id,$taxonomy.'_relationships');
    wp_update_term_count(array_unique(array_merge(array_map('intval',array_column($before,'term_taxonomy_id')),$ids)),$taxonomy);
}
function rf_import_reject_term_save($post_id,$taxonomy,$snapshot,$reason) {
    rf_term_audit_write('term_save_unresolved',['product_id'=>(int)$post_id,'taxonomy'=>$taxonomy,'reason'=>$reason]);
    $message='Attribute translation is unavailable. The previous attribute links were restored; please ask an administrator to review the dictionary.';
    // WooCommerce перехватывает это исключение и показывает ошибку admin/AJAX/REST.
    if(class_exists('WC_Data_Exception'))throw new WC_Data_Exception('rf_term_save_rejected',$message,409);
    throw new RuntimeException($message);
}
// Не создаём одноимённый перевод вместо уже существующего значения.
function rf_import_preserve_term_groups_on_save($post_id,$terms,$tt_ids,$taxonomy,$append,$old_tt_ids) {
    $callback=['WPML_Terms_Translations','set_object_terms_action'];
    $key=(int)$post_id.'|'.$taxonomy;
    if(!empty($GLOBALS['rf_term_save_mapping'][$key]))return;
    if(!str_starts_with($taxonomy,'pa_')||get_post_type($post_id)!=='product')return call_user_func_array($callback,func_get_args());
    global $wpdb;
    $transaction=$GLOBALS['rf_term_transactions'][$key]??rf_import_transaction_begin();
    $snapshot=$GLOBALS['rf_term_before'][$key]??rf_import_raw_relationships($post_id,$taxonomy,true);
    $previous=apply_filters('wpml_current_language',null);
    $GLOBALS['rf_term_save_mapping'][$key]=true;
    try{
        $lang=apply_filters('wpml_element_language_code',null,['element_id'=>(int)$post_id,'element_type'=>'post_product']);
        if(!$lang)rf_import_reject_term_save($post_id,$taxonomy,$snapshot,'missing_product_language');
        $current=rf_import_raw_relationships($post_id,$taxonomy);
        $mapped=[];$changed=false;
        foreach($current as $relation){
            $ttid=(int)$relation['term_taxonomy_id'];
            $source=$wpdb->get_row($wpdb->prepare("SELECT tt.term_id,i.language_code AS lang,i.trid FROM {$wpdb->term_taxonomy} tt LEFT JOIN {$wpdb->prefix}icl_translations i ON i.element_id=tt.term_taxonomy_id AND i.element_type=CONCAT('tax_',tt.taxonomy) WHERE tt.term_taxonomy_id=%d AND tt.taxonomy=%s",$ttid,$taxonomy),ARRAY_A);
            if(!$source||!$source['trid'])rf_import_reject_term_save($post_id,$taxonomy,$snapshot,'missing_term_language');
            if($source['lang']===$lang){$mapped[$ttid]=$relation;continue;}
            $ids=$wpdb->get_col($wpdb->prepare("SELECT tt.term_taxonomy_id FROM {$wpdb->term_taxonomy} tt JOIN {$wpdb->prefix}icl_translations i ON i.element_id=tt.term_taxonomy_id AND i.element_type=CONCAT('tax_',tt.taxonomy) WHERE tt.taxonomy=%s AND i.trid=%d AND i.language_code=%s",$taxonomy,(int)$source['trid'],$lang));
            if(count($ids)!==1)rf_import_reject_term_save($post_id,$taxonomy,$snapshot,'missing_or_ambiguous_translation');
            $target=(int)$ids[0];$mapped[$target]=['term_taxonomy_id'=>$target,'term_order'=>(int)$relation['term_order']];$changed=true;
        }
        if(!$changed){
            $result=call_user_func_array($callback,func_get_args());
            rf_import_transaction_end($transaction,true);$transaction=null;return $result;
        }
        // Точные сырые связи исключают повторный перевод ID фильтрами wp_remove_object_terms.
        rf_import_replace_relationships($post_id,$taxonomy,array_values($mapped));
        rf_term_audit_write('term_save_mapped_existing',['product_id'=>(int)$post_id,'taxonomy'=>$taxonomy,'language'=>$lang,'before_ttids'=>array_map('intval',array_column($current,'term_taxonomy_id')),'after_ttids'=>array_keys($mapped),'success'=>true]);
        rf_import_transaction_end($transaction,true);$transaction=null;
    }catch(Throwable $error){
        if($transaction){
            try{rf_import_transaction_end($transaction,false);}catch(Throwable $rollback_error){error_log('RaceFinder: attribute rollback requires raw snapshot recovery');}
            $transaction=null;
        }
        // Если сторонний код успел завершить транзакцию, восстанавливаем из сырого снимка.
        if(rf_import_raw_relationships($post_id,$taxonomy)!=$snapshot)rf_import_replace_relationships($post_id,$taxonomy,$snapshot);
        wp_cache_delete((int)$post_id,$taxonomy.'_relationships');
        rf_term_audit_write('term_save_rejected_restored',['product_id'=>(int)$post_id,'taxonomy'=>$taxonomy,'restored_ttids'=>array_map('intval',array_column($snapshot,'term_taxonomy_id'))]);
        throw $error;
    }finally{unset($GLOBALS['rf_term_before'][$key],$GLOBALS['rf_term_transactions'][$key],$GLOBALS['rf_term_save_mapping'][$key]);do_action('wpml_switch_language',$previous);}
}
add_action('wp_loaded',function(){
    $callback=['WPML_Terms_Translations','set_object_terms_action'];$priority=has_action('set_object_terms',$callback);
    if($priority!==false){remove_action('set_object_terms',$callback,$priority);add_action('set_object_terms','rf_import_preserve_term_groups_on_save',$priority,6);}
},100);
add_action('shutdown',function(){
    foreach(array_reverse($GLOBALS['rf_term_transactions']??[],true) as $key=>$transaction){
        try{rf_import_transaction_end($transaction,false);}catch(Throwable $error){error_log('RaceFinder: unfinished attribute transaction could not be rolled back');}
    }
    unset($GLOBALS['rf_term_transactions'],$GLOBALS['rf_term_before']);
},0);

// WP_Error из wp_set_object_terms может обойти завершающий action: не отдаём ложный успех.
function rf_import_abort_unfinished_terms() {
    $pending=array_diff_key($GLOBALS['rf_term_transactions']??[],$GLOBALS['rf_term_save_mapping']??[]);
    if(!$pending)return;
    foreach(array_reverse($pending,true) as $key=>$transaction){
        try{rf_import_transaction_end($transaction,false);}catch(Throwable $rollback_error){error_log('RaceFinder: unfinished attribute save requires raw snapshot recovery');}
        [$id,$taxonomy]=explode('|',$key,2);
        $before=$GLOBALS['rf_term_before'][$key]??[];
        if(rf_import_raw_relationships((int)$id,$taxonomy)!=$before)rf_import_replace_relationships((int)$id,$taxonomy,$before);
        wp_cache_delete((int)$id,$taxonomy.'_relationships');
        unset($GLOBALS['rf_term_transactions'][$key],$GLOBALS['rf_term_before'][$key]);
    }
    rf_import_reject_term_save(0,'',[],'unfinished_core_term_save');
}
add_action('woocommerce_after_product_object_save','rf_import_abort_unfinished_terms',PHP_INT_MAX);
add_action('woocommerce_process_product_meta','rf_import_abort_unfinished_terms',PHP_INT_MAX);
add_filter('rest_request_after_callbacks',function($response){
    try{rf_import_abort_unfinished_terms();}catch(Throwable $error){return new WP_Error('rf_term_save_rejected',$error->getMessage(),['status'=>409]);}
    return $response;
},PHP_INT_MAX);
add_filter('wp_redirect',function($location){
    try{rf_import_abort_unfinished_terms();}catch(Throwable $error){wp_die(esc_html($error->getMessage()),'Attribute save failed',['response'=>409]);}
    return $location;
},PHP_INT_MAX);
